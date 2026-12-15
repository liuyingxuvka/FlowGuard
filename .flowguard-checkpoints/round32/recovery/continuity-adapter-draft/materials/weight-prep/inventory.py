"""Offline, source-only GW8/GW10 inventory. No product import, test runner or gate verdict."""
import argparse
import ast
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re
import tomllib

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[1]
OLD = '1978ef770b86001ab427941ea8888c304fefbe3d'
NEXT = 'a3af5be6c0b4c46c1a6f3fe2f2c3139ca9ac7550'
STATUS = 'draft, static source inspection only, completeness review outstanding'
OPTION_GROUPS = ('visible_options', 'manually_parsed_public_options',
                 'compatibility_only_options', 'refusal_only_options')
FORM_GROUPS = ('forms', 'within_form_controls', 'read_only_or_out_of_scope')
CLI = 'flowguard/intent/cli.py'
API = 'flowguard/intent/api.py'
CFG = 'flowguard/intent/config.py'
STORE = 'flowguard/structure/store.py'
SRC = 'flowguard/intent/sources.py'
DOC = 'flowguard/intent/docs.py'
MARK = 'flowguard/intent/anchor_syntax.py'
LEDGER = 'flowguard/intent/ledger.py'
REQUEST = 'flowguard/map/requests.py'
REGISTRY = 'flowguard/structure/readers/registry.py'
ECMA = 'flowguard/structure/readers/ecma.py'
PLUGIN = 'flowguard/intent/plugin.py'
VITEST = 'flowguard/intent/vitest.py'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(items, what):
    items = list(items)
    require(len(items) == len(set(items)), 'duplicate ' + what)
    return items


def pairs(items):
    unique((k for k, v in items), 'JSON key')
    return dict(items)


def read_draft(name):
    raw = (BASE / 'proof/weight' / name).read_bytes()
    return json.loads(raw, object_pairs_hook=pairs), sha256(raw).hexdigest()


def definition(node, name):
    matches = [n for n in node.body if getattr(n, 'name', '') == name or
               isinstance(n, ast.Assign) and any(getattr(t, 'id', '') == name for t in n.targets)]
    require(len(matches) == 1, 'missing or ambiguous definition ' + name)
    return matches[0]


def literal(node, key):
    return ast.literal_eval(definition(node, key).value)


def keyword(call, key):
    return next((k.value for k in call.keywords if k.arg == key), None)


def method_calls(node, name):
    return sorted((n for n in ast.walk(node) if isinstance(n, ast.Call)
                   and getattr(n.func, 'attr', '') == name), key=lambda n: n.lineno)


class Sources:
    def __init__(self, folder, pin):
        self.root = BASE / 'audit/authcheck' / folder
        head = (self.root / '.git/HEAD').read_text(encoding='ascii').strip()
        if head.startswith('ref: '):
            ref = head[5:]
            require(re.fullmatch('refs/heads/[a-zA-Z0-9_-]+', ref), 'unreviewed HEAD reference')
            head = (self.root / '.git' / ref).read_text(encoding='ascii').strip()
        require(head == pin, 'HEAD changed, review this checkout and its form mapping first')
        self.pin, self.digests, self.trees = pin, {}, {}

    def text(self, file):
        path = (self.root / file).resolve()
        require(path.is_relative_to(self.root) and file.startswith(('tests/', 'flowguard/'))
                or file == 'pyproject.toml' and path.parent == self.root, 'unexpected source path')
        raw = path.read_bytes()
        self.digests[file] = sha256(raw).hexdigest()
        return raw.decode('utf-8-sig')

    def tree(self, file):
        if file not in self.trees:
            self.trees[file] = ast.parse(self.text(file))
        return self.trees[file]

    def at(self, file, symbol):
        node = self.tree(file)
        for part in symbol.split('.'):
            node = definition(node, part)
        return node.lineno

    def evidence(self, inventory):
        sites = {}
        for group in FORM_GROUPS:
            for row in inventory[group]:
                file, _, names = row['owner'].partition(':')
                self.tree(file)
                sites[row['id']] = {name: self.at(file, name) for name in names.split(',') if name}
                if row['evidence'] and row['evidence'] not in self.digests:
                    self.text(row['evidence'])
        return sites


def parse_main(tree):
    """The two audited files use simple assignments and one top-level parser factory."""
    main = definition(tree, 'main')
    commands = literal(tree, 'COMMANDS')
    refused = [*literal(tree, 'REMOVED_COMMANDS'), *literal(tree, 'EARLIER_COMMANDS')]
    data = dict(command_names=list(commands), operations=[], positionals=[],
                **{group: [] for group in OPTION_GROUPS}, refusal_only_commands=refused)
    scopes, seen = {}, []
    manual = [n for n in ast.walk(main) if isinstance(n, ast.Compare) and isinstance(n.ops[0], ast.In)
              and ast.unparse(n.comparators[0]) == 'argv']
    for node in manual:
        name = ast.literal_eval(node.left)
        require(name == '--root', 'unclassified manual option')
        data[OPTION_GROUPS[1]].append(dict(scope='', spelling=name, line=node.lineno, takes='project directory'))
    require(len(manual) == 1, 'manual root processing changed')
    nested = definition(main, 'add_parser')
    factory, = method_calls(nested, 'add_parser')
    require(ast.unparse(factory.func) == 'commands.add_parser', 'changed command factory')
    call_counts = Counter()

    def visit(call):
        if isinstance(call, ast.Name):
            return scopes[call.id]
        name = ast.unparse(call.func)
        if name == 'argparse.ArgumentParser':
            return ''
        if name == 'add_parser':
            command = ast.literal_eval(call.args[0])
            seen.append(command)
            return command
        if not isinstance(call.func, ast.Attribute) or call.func.attr not in (
                'add_argument', 'add_subparsers', 'add_parser'):
            return None
        method = call.func.attr
        call_counts[method] += 1
        scope = visit(call.func.value)
        require(scope is not None, 'unresolved parser scope')
        if method == 'add_subparsers':
            return scope
        args = [ast.literal_eval(a) for a in call.args]
        require(args and all(isinstance(a, str) and a for a in args), 'unclassified parser arguments')
        if method == 'add_parser':
            require(len(args) == 1 and keyword(call, 'aliases') is None, 'operation aliases require review')
            data['operations'].append(dict(scope=scope, name=args[0], line=call.lineno))
            return scope + ' ' + args[0]
        action = keyword(call, 'action')
        if isinstance(action, ast.Name):
            require(action.id in ('_RemovedOption', '_KindOption'), 'unreviewed action')
        elif action is not None:
            require(ast.literal_eval(action) in ('version', 'store_true', 'append'), 'unreviewed action')
        if keyword(call, 'help') is not None:
            require(isinstance(keyword(call, 'help'), ast.Constant), 'review hidden option')
        for spelling in args:
            row = dict(scope=scope, spelling=spelling, line=call.lineno)
            if not spelling.startswith('-'):
                group = 'positionals'
            elif getattr(action, 'id', '') == '_RemovedOption':
                group = OPTION_GROUPS[3]
            elif getattr(action, 'id', '') == '_KindOption':
                group = OPTION_GROUPS[2]
                check = definition(definition(tree, '_KindOption'), '__call__')
                compares = [n for n in ast.walk(check) if isinstance(n, ast.Compare)]
                removed, accepted = [ast.literal_eval(n.comparators[0]) for n in compares]
                require(isinstance(compares[0].ops[0], ast.In) and isinstance(compares[1].ops[0], ast.NotEq),
                        'compatibility condition changed')
                row.update(accepted_value=accepted, removed_values=list(removed))
            else:
                group = OPTION_GROUPS[0]
            data[group].append(row)
        return None

    for stmt in main.body:
        if isinstance(stmt, (ast.Assign, ast.Expr)) and isinstance(stmt.value, ast.Call):
            value = visit(stmt.value)
            if isinstance(stmt, ast.Assign) and value is not None:
                scopes[stmt.targets[0].id] = value
    for method, count in call_counts.items():
        require(len(method_calls(main, method)) == count + int(method == 'add_parser'), 'missed parser call')
    require(sorted(seen) == sorted(commands), 'command inventory disagrees with parser')
    return data


def cli_counts(data):
    commands = unique(data['command_names'], 'command')
    operations = unique(((r['scope'], r['name']) for r in data['operations']), 'operation')
    require(commands and all(s in commands and n for s, n in operations), 'invalid operation')
    valid = {'', *commands, *(s + ' ' + n for s, n in operations)}
    grouped = []
    counted = set()
    for group in OPTION_GROUPS:
        keys = unique(((r['scope'], r['spelling']) for r in data[group]), 'option')
        require(all(s in valid and re.fullmatch(r'--[a-zA-Z0-9][a-zA-Z0-9-]*|-[a-zA-Z0-9]', k)
                    and k not in ('--help', '-h') for s, k in keys), 'invalid option')
        require(not counted.intersection(keys), 'option belongs to multiple groups')
        counted.update(keys)
        grouped.append(set(keys))
    visible, manual, compatibility, _ = grouped
    result = dict(commands=len(commands), operations=len(operations))
    for key, items in [('visible', visible), ('public', visible | manual),
                       ('accepted', visible | manual | compatibility)]:
        result[key + '-scoped'] = len(items)
        result[key + '-distinct'] = len({n for s, n in items})
    return result


def read_cli(src):
    tree = src.tree(CLI)
    data = parse_main(tree)
    pyproject = tomllib.loads(src.text('pyproject.toml'))
    require(pyproject['project']['scripts'] == {'flowguard': 'flowguard.__main__:main'} and
            'from .intent.cli import main as intent_main' in src.text('flowguard/__main__.py') and
            'return screen(cfg)' in src.text(CLI), 'entry point needs review')
    plugin = method_calls(src.tree(PLUGIN), 'addoption')
    vitest = method_calls(src.tree(VITEST), 'add_argument')
    require(ast.literal_eval(vitest[0].args[0]) == 'step', 'Vitest interface changed')
    tools = dict(pytest_plugin=[ast.literal_eval(call.args[0]) for call in plugin],
                 vitest_adapter_operations=list(ast.literal_eval(keyword(vitest[0], 'choices'))),
                 vitest_adapter_options=[ast.literal_eval(call.args[0]) for call in vitest[1:]],
                 argparse_help=['-h', '--help'])
    counts = cli_counts(data)
    fields = ('top_level_commands', 'operation_spellings_by_scope', 'distinct_visible_argparse_options_excluding_help',
              'visible_argparse_options_by_scope_excluding_help', 'distinct_public_options_including_manually_parsed',
              'public_options_by_scope_including_manually_parsed', 'distinct_recognized_options_including_hidden_noop')
    keys = ('commands', 'operations', 'visible-distinct', 'visible-scoped',
            'public-distinct', 'public-scoped', 'accepted-distinct')
    return dict(source=src.pin, status=STATUS, entry_points=['python -m flowguard', 'flowguard'],
                bare_entry_behavior='brief without new-task', **data,
                counts={label: counts[key] for label, key in zip(fields, keys, strict=True)},
                separate_tool_surfaces=tools)


def form_counts(data):
    seen = set()
    for group in FORM_GROUPS:
        for row in data[group]:
            name = row['id']
            require(isinstance(name, str) and name and name not in seen, 'invalid or duplicate form')
            seen.add(name)
            for key in ('owner', 'syntax', 'evidence'):
                require(isinstance(row[key], str) and (row[key] or key == 'evidence' and group == FORM_GROUPS[2]),
                        'missing field of ' + name)
    n = len(data['forms'])
    require(n > 0, 'no forms')
    return {'forms-only': n, 'forms-and-controls': n + len(data[FORM_GROUPS[1]]), 'excluded': len(data[FORM_GROUPS[2]])}


def ids(rows):
    return {r['id'] for r in rows}


def facts(src):
    config = literal(src.tree(STORE), 'FLOWGUARD_KEYS')
    require(config.pop('ledger') == 'a table', 'ledger is no longer a table')
    scope, = [node for node in ast.walk(definition(src.tree(CFG), 'load_config'))
              if isinstance(node, ast.For) and ast.unparse(node.target) == 'name']
    for key in ast.literal_eval(scope.iter):
        config['ledger.' + key] = 'an array of nonempty strings'
    rule = definition(src.tree(API), 'rule')
    known = definition(src.tree(SRC), 'KNOWN_KEYS').value
    require(ast.unparse(known.elts[-1]) == '*REVIEW_KEYS', 'known fields need review')
    outputs = dict(configuration=config,
                   sdk=literal(src.tree('flowguard/intent/__init__.py'), '__all__'),
                   api_exports=literal(src.tree(API), '__all__'),
                   rule_parameters=[a.arg for a in (*rule.args.args, *rule.args.kwonlyargs)],
                   keyword_only=[a.arg for a in rule.args.kwonlyargs],
                   extras=[v.arg for v in (rule.args.vararg, rule.args.kwarg) if v],
                   catalog_required=literal(src.tree(SRC), 'RULE_KEYS'),
                   catalog_optional=literal(src.tree(SRC), 'RULE_OPTIONAL') if src.pin == NEXT else (),
                   known_actions=literal(src.tree(SRC), 'ACTS'),
                   known_fields=[ast.literal_eval(n) for n in known.elts[:-1]] + list(literal(src.tree(SRC), 'REVIEW_KEYS')),
                   ledger_fields=sorted(literal(src.tree(LEDGER), 'FIELDS')),
                   ledger_review=literal(src.tree(LEDGER), 'REVIEWED'),
                   ledger_legacy=ast.unparse(definition(src.tree(LEDGER), '_LEGACY_RULE_MARKERS').value),
                   generate=literal(src.tree(DOC), 'KINDS'),
                   archive={key: sorted(literal(src.tree(REQUEST), key)) for key in
                            ('KINDS', 'REPLIES', 'CHOICE_FIELDS', 'RETIRE_FIELDS')},
                   extensions=literal(src.tree(REGISTRY), 'SUFFIXES'))
    head = definition(src.tree(MARK), '_HEAD').value
    outputs['comment_tokens_including_retired'] = ast.literal_eval(head.args[0]).split('(')[1].split(')')[0].split('|')
    return outputs


def added_forms():
    return [
        dict(id='comment.rule.function', category='source-comment',
             syntax='flowguard: rule ID above a governed function or method',
             owner=SRC + ':_linked,linked_catalog', evidence='tests/intent_engine/test_rule_pointers.py',
             purpose='Resolve the rule at a production declaration and compare changes in its scope.',
             languages='Python and JS/TS'),
        dict(id='comment.rule.test', category='source-comment',
             syntax='flowguard: rule ID above a statically named test',
             owner=SRC + ':_linked,_test_name', evidence='tests/intent_engine/test_rule_pointers.py',
             purpose='Link a test name for navigation. It supplies neither a production site nor an execution outcome.',
             languages='Python and JS/TS'),
        dict(id='markdown.reference', category='markdown',
             syntax='<!-- flowguard: reference --> on the first line',
             owner=DOC + ':_reference,_reference_notes', evidence='tests/intent_engine/test_reference_docs.py',
             purpose='Opt into advisory comparison of reference prose with available declarations and project paths.',
             recognized_claims=['columns', 'range', 'values', 'ON DELETE', 'path', 'removed name'])]


def map_forms(original, src, before, after):
    """Human classifications are explicit. Reject a changed schema instead of silently inheriting the old rows."""
    current = deepcopy(original)
    current.update(source=src.pin, status=STATUS, reviewed_complete=False)
    require({'config.' + key for key in before['configuration']} ==
            {s for s in ids(original['forms']) if s.startswith('config.')}, 'unmatched configuration')
    require({'catalog.known.' + key for key in before['known_actions']} ==
            {s for s in ids(original['forms']) if s.startswith('catalog.known.')}, 'unmatched known action')
    require({'markdown.generate.' + key for key in before['generate']} ==
            {s for s in ids(original['forms']) if s.startswith('markdown.generate.')}, 'unmatched generated kind')
    for key in ('catalog_required', 'known_actions', 'known_fields', 'ledger_fields', 'ledger_review', 'ledger_legacy',
                'generate', 'archive'):
        require(before[key] == after[key], 'review ' + key)
    require(after['configuration'] == {k: v for k, v in before['configuration'].items() if k != 'check_lines'}
            and 'check_lines' in before['configuration'], 'review current configuration')
    require("'check_lines': 'an integer'" in ast.unparse(definition(src.tree(STORE), '_HISTORICAL_FLOWGUARD_KEYS'))
            and 'unknown key check_lines was removed in 8.0' in src.text(STORE), 'configuration migration changed')
    require(after['catalog_optional'] == ('every_task',) and "value['every_task'] is not True" in src.text(SRC),
            'review catalog options')
    for key in ('sdk', 'api_exports'):
        require('states' in before[key] and [k for k in before[key] if k != 'states'] == after[key],
                'review ' + key)
    retired = literal(src.tree(API), '_RETIRED_RULE_OPTIONS')
    require(before['rule_parameters'][4:9] == list(retired) and
            before['rule_parameters'][:4] + before['rule_parameters'][9:] == after['rule_parameters'] and
            after['keyword_only'] == ['equivalent', 'quote', 'anchor'] and
            after['extras'] == ['legacy', 'options'], 'review rule signature')
    require(after['comment_tokens_including_retired'] == before['comment_tokens_including_retired'] + ['rule']
            and "if kind == 'states':" in src.text(MARK) and "if spelling == 'rule':" in src.text(MARK)
            and 'rule_pointer(' in src.text(ECMA)
            and "test_links=tests" in src.text(SRC), 'review comment readers')
    require(literal(src.tree(DOC), 'REFERENCE') == '<!-- flowguard: reference -->', 'reference marker changed')
    require({k for k in before['extensions'] if k not in after['extensions']} ==
            literal(src.tree(REGISTRY), '_RETIRED_SUFFIXES') and
            all(before['extensions'].get(k) == v for k, v in after['extensions'].items()), 'reader scope changed')
    migration = {
        'config.check_lines': ('Remove the key and use show --last --full after the check.',
                               STORE + ':project_config', 'test_excluded_files.py'),
        'sdk.states': ('Write an ordinary test or use a rule with rows.', API + ':REMOVED', 'test_retired_bindings.py')}
    for key, advice in retired.items():
        migration['sdk.rule.' + key] = (advice, API + ':_RETIRED_RULE_OPTIONS', 'test_retired_bindings.py')
    for group in FORM_GROUPS[:2]:
        active = []
        for row in current[group]:
            name = row['id']
            if name in migration:
                advice, owner, proof = migration[name]
                row.update(category='excluded', owner=owner, evidence='tests/intent_engine/' + proof,
                           state='refusal-only in current input', purpose=advice)
                row.pop('status', None)
                current['read_only_or_out_of_scope'].append(row)
                continue
            if name == 'sdk.rule.equivalent':
                row.update(purpose='Retain validated pairs in saved rules and signatures after probe retirement.',
                           evidence='tests/intent_engine/test_retired_bindings.py')
            if name == 'comment.observed.calibrated-by':
                row.update(evidence='tests/intent_engine/test_named_tests.py',
                           review='Existing selector grammar. Review changes in validation separately.')
            active.append(row)
        current[group] = active
    require(set(migration) <= ids(current['read_only_or_out_of_scope']), 'missing migration')
    current['forms'].extend(added_forms())
    current['within_form_controls'].append(dict(
        id='catalog.rule.every-task', category='catalog', syntax='[rule.ID] every_task = true',
        owner=SRC + ':_rule_entry', evidence='tests/intent_engine/test_saved_keys_80.py',
        purpose='Apply an existing catalog rule in every task. Omit for default scope. False is invalid.'))
    current['read_only_or_out_of_scope'].append(dict(
        id='setup.owner-region', category='excluded', syntax='<!-- flowguard:owner-start --> ... <!-- flowguard:owner-end -->',
        owner=DOC + ':owner_region,replace_owner_region', evidence='tests/intent_engine/test_docs.py',
        state='generated from catalog', purpose='Delivery of every_task rules to shared instructions.'))
    counts = form_counts(current)
    current['counts'] = dict(candidate_forms=counts['forms-only'],
                             candidate_forms_by_category=dict(sorted(Counter(r['category'] for r in current['forms']).items())),
                             recorded_within_form_controls=len(current['within_form_controls']),
                             candidate_forms_plus_recorded_controls=counts['forms-and-controls'])
    return current


def transitions(a, b, groups, key):
    def identities(data):
        return {key(row): name for name in groups for row in data[name]}
    old, new = identities(a), identities(b)
    return [dict(item=k, reference=old.get(k), candidate=new.get(k))
            for k in sorted(old.keys() | new.keys()) if old.get(k) != new.get(k)]


def products():
    olds, news = Sources('old-src', OLD), Sources('next-src', NEXT)
    old_cli, cli_sha = read_draft('cli_70.draft.json')
    forms, forms_sha = read_draft('forms_70.draft.json')
    parsed = read_cli(olds)
    for key, value in parsed.items():
        if key != 'status':
            require(old_cli[key] == value, 'baseline parser does not reproduce ' + key)
    candidate = read_cli(news)
    candidate.update(reviewed_complete=False, pytest_refusal_only=['--flowguard-deep'])
    require('--flowguard-deep was removed in 8.0' in news.text(PLUGIN) and
            "options.task not in (None, '-')" in news.text(CLI), 'review input or adapter options')
    before, after = facts(olds), facts(news)
    mapped = map_forms(forms, news, before, after)
    old_counts, new_counts = form_counts(forms), form_counts(mapped)
    require(old_counts['forms-only'] == forms['counts']['baseline_forms'] and
            old_counts['forms-and-controls'] == forms['counts']['baseline_forms_plus_recorded_controls'],
            'baseline totals disagree with reconstructed draft')
    refs, dest = olds.evidence(forms), news.evidence(mapped)
    changes = transitions(forms, mapped, FORM_GROUPS, lambda r: r['id'])
    selection = transitions(old_cli, candidate, (*OPTION_GROUPS, 'positionals'),
                            lambda r: (r['scope'] + ' ' + r['spelling']).strip())
    report = dict(status=STATUS, reviewed_complete=False, reference=OLD, candidate=NEXT,
                  input_sha256={'cli_70.draft.json': cli_sha, 'forms_70.draft.json': forms_sha},
                  cli_counts=dict(reference=cli_counts(old_cli), candidate=cli_counts(candidate)),
                  command_changes={k: [old_cli[k], candidate[k]] for k in ('command_names', 'separate_tool_surfaces')
                                   if old_cli[k] != candidate[k]},
                  operations_changed=[(r['scope'], r['name']) for r in old_cli['operations']] !=
                                     [(r['scope'], r['name']) for r in candidate['operations']],
                  parser_changes=selection,
                  adapter_review='pytest still parses --flowguard-deep but rejects it in configuration',
                  form_counts=dict(reference=old_counts, candidate=new_counts),
                  form_changes=changes,
                  changed_within_same_group=[r['id'] for group in FORM_GROUPS for r in mapped[group]
                                             if r['id'] in ids(forms[group]) and r not in forms[group]],
                  extracted_facts=dict(reference=before, candidate=after),
                  owner_definition_lines=dict(reference=refs, candidate=dest),
                  public_input_sha256=dict(reference=olds.digests, candidate=news.digests))
    return {'cli_80.draft.json': candidate, 'forms_80.draft.json': mapped, 'diff.draft.json': report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true', help='regenerate the three local draft files')
    args = parser.parse_args()
    docs = products()
    for name, value in docs.items():
        file = HERE / name
        require(not file.is_symlink(), 'unexpected symbolic link')
        raw = (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
        if args.write:
            file.write_bytes(raw)
        else:
            require(file.read_bytes() == raw, 'draft changed: ' + name)
    print('Source review only. No gate decision.')
    for key in ('cli_counts', 'form_counts'):
        print(key, docs['diff.draft.json'][key])


if __name__ == '__main__':
    main()
