"""Synthetic inputs for the local counter. This file does not open either product tree."""
import ast
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from inventory import cli_counts, form_counts, parse_main, transitions, FORM_GROUPS


FIXTURE = """
COMMANDS = {'read': 'read', 'write': 'write'}
REMOVED_COMMANDS = {}
EARLIER_COMMANDS = {}
class _KindOption:
    def __call__(self, values):
        if values in ('old1', 'old2'):
            refuse()
        elif values != 'request':
            error()
def main(argv):
    if '--root' in argv:
        remove_root()
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers()
    def add_parser(name):
        return commands.add_parser(name)
    add_parser('read').add_argument('file', nargs='?')
    writer = add_parser('write')
    ops = writer.add_subparsers()
    add = ops.add_parser('add')
    writer.add_argument('--id')
    add.add_argument('--id')
    add.add_argument('--kind', action=_KindOption)
    add.add_argument('--deep', action=_RemovedOption)
"""


def read(text=FIXTURE):
    return parse_main(ast.parse(text))


class Controls(unittest.TestCase):
    def test_scoped_spellings_and_manual_option(self):
        data = read()
        self.assertEqual(cli_counts(data), {
            'commands': 2, 'operations': 1, 'public-scoped': 3, 'public-distinct': 2,
            'visible-scoped': 2, 'visible-distinct': 1, 'accepted-scoped': 4, 'accepted-distinct': 3})
        self.assertEqual(data['positionals'][0]['scope'], 'read')
        self.assertEqual(data['refusal_only_options'][0]['spelling'], '--deep')
        self.assertEqual(data['compatibility_only_options'][0]['removed_values'], ['old1', 'old2'])

    def test_adding_an_option_is_visible(self):
        data = read(FIXTURE + "    add.add_argument('--new')\n")
        self.assertEqual(cli_counts(data)['public-distinct'], 3)

    def test_unknown_action_or_manual_option_stops_extraction(self):
        with self.assertRaises(ValueError):
            read(FIXTURE.replace('_RemovedOption', '_Unknown'))
        with self.assertRaises(ValueError):
            read(FIXTURE.replace('--root', '--elsewhere'))

    def test_untracked_branch_stops_extraction(self):
        with self.assertRaises(ValueError):
            read(FIXTURE + "    if condition: writer.add_argument('--something')\n")

    def test_repeated_wrong_scope_or_overlapping_option(self):
        for group, scope in [('visible_options', 'write'), ('compatibility_only_options', 'write'),
                             ('visible_options', 'none')]:
            data = read()
            data[group].append(dict(scope=scope, spelling='--id'))
            with self.assertRaises(ValueError):
                cli_counts(data)

    def test_form_categories_move_without_double_count(self):
        row = dict(id='a', owner='reader', syntax='a', evidence='tests')
        original = dict(forms=[row, dict(row, id='b')], within_form_controls=[dict(row, id='c')],
                        read_only_or_out_of_scope=[])
        candidate = deepcopy(original)
        candidate['read_only_or_out_of_scope'].append(candidate['forms'].pop())
        self.assertEqual(form_counts(candidate), {'forms-only': 1, 'forms-and-controls': 2, 'excluded': 1})
        self.assertEqual(transitions(original, candidate, FORM_GROUPS, lambda r: r['id']),
                         [dict(item='b', reference='forms', candidate='read_only_or_out_of_scope')])
        candidate['within_form_controls'].append(row)
        with self.assertRaises(ValueError):
            form_counts(candidate)

    def test_missing_evidence(self):
        with self.assertRaises(ValueError):
            form_counts(dict(forms=[dict(id='a', owner='r', syntax='a', evidence='')],
                             within_form_controls=[], read_only_or_out_of_scope=[]))


if __name__ == '__main__':
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Controls)
    result = unittest.TestResult()
    suite.run(result)
    print('Synthetic inventory controls:', result.testsRun, 'cases,', len(result.failures), 'failures,',
          len(result.errors), 'errors')
    for test, error in result.failures + result.errors:
        print(test.id(), error.splitlines()[-1])
    sys.exit(0 if result.wasSuccessful() and result.testsRun else 1)
