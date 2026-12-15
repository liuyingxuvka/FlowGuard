from pathlib import Path
exec(Path('../audit/u1b/reader.py').read_text().split("edit('intent/anchor_syntax.py',")[0])

helper = '''def _rule_pointers(graph):
    """Sparse reader facts. anchors.collect already loads this part with the other comments in a check."""
    return {file: data['rule_pointers'] for file, _, data in graph._kinds('rule_pointers') if data.get('rule_pointers')}


def _previous_pointers(change, current):
    """Unchanged files retain their links. An old name and an excluded file both need their own source."""
    from flowguard.map.common import is_test_file
    from flowguard.structure.readers.registry import ECMA, language_for
    previous = current.copy()
    removed = change.newly_excluded()[0]
    for file in change.baseline_paths() | removed.keys():
        if language_for(file) not in ('python', *ECMA):
            continue
        previous.pop(file, None)
        raw = change.graph._baseline_bytes(change.baseline, file)
        if not raw or b'flowguard:' not in raw or b'rule' not in raw:
            continue
        rows = (change.graph._baseline_part(change.baseline, file, removed[file], 'rule_pointers', is_test_file(file))
                if file in removed else change.old_part(file, 'rule_pointers'))
        if rows:
            previous[file] = rows
    return previous


def _linked(cfg, found, rows):
    """Attach locations to a copy of the catalog. A test name never becomes a governed function."""
    from flowguard.map.common import is_test_file
    from .deps import test_scope, _patterns, _pytest_options
    if not rows:
        return found, {}
    sites, tests, broken = {}, {}, {}
    options, within = _pytest_options(cfg), test_scope(cfg)
    functions = _patterns(options, 'python_functions', ['test'])
    classes = _patterns(options, 'python_classes', ['Test'])

    def fits(label, patterns):
        return any(label.startswith(pattern) or fnmatch.fnmatchcase(label, pattern) for pattern in patterns)

    for file, links in sorted(rows.items()):
        python = file.endswith('.py')
        test_path = python and within(file)
        for link in links:
            identifier, problem, name = link['id'], link['problem'], link['name']
            test = link['test']
            if not problem and identifier not in found.rules:
                problem = 'no current rule with this id'
            if not problem and (test_path or is_test_file(file)):
                parts = name.split('.')
                if test_path and len(parts) <= 2 and fits(parts[-1], functions) and all(
                        fits(part, classes) for part in parts[:-1]):
                    test = '::'.join(parts)
                elif not test:
                    problem = 'no statically named test at this comment'
            if problem:
                broken.setdefault((file, identifier, name or test, problem), link['line'])
            elif test:
                tests.setdefault(identifier, []).append(f'{file}::{test}')
            else:
                sites.setdefault(identifier, set()).add(f'{file}:{name}')
    rules = dict(found.rules)
    for identifier in sites.keys() | tests.keys():
        rule = rules[identifier]
        places = tuple(dict.fromkeys((*rule.sites, *sorted(sites.get(identifier, ())))))
        rules[identifier] = replace(rule, sites=places, test_links=tuple(tests.get(identifier, ())))
    return replace(found, rules=rules), broken


def linked_catalog(cfg, graph, current, *, change=None, previous=None):
    """Use the same snapshot for navigation, the check and removals. Never mutate a cached catalog."""
    rows = _rule_pointers(graph)
    current, broken = _linked(cfg, current, rows)
    prior = {}
    compare = change is not None and change.baseline and previous is not None
    if compare:
        previous, prior = _linked(cfg, previous, _previous_pointers(change, rows))
    issues = list(current.issues)
    for key, line in broken.items():
        file, identifier, name, problem = key
        place = f'{file}:{line}'
        subject = f'rule.{identifier}' if identifier else 'rule'
        issues.append(_input(f'rule-site:{subject}:{file}:{line}', subject, place, [f'{place} {problem}'],
                             'correct the flowguard: rule ID comment or restore its rule', (file,),
                             fresh=bool(compare and key not in prior)))
    return replace(current, issues=issues), previous


'''
edit('intent/sources.py',[
    ('    every_task: bool = False\n    sites:', '    every_task: bool = False\n    test_links: tuple = ()\n    sites:'),
    ('def catalog_sites(graph, entries, change=None, *, semantic_rules=False):',
     helper + 'def catalog_sites(graph, entries, change=None, *, semantic_rules=False, previous=None):'),
    ('                    then = catalog(change.cfg, change.baseline).rules',
     '                    then = (previous or catalog(change.cfg, change.baseline)).rules'),
    ('    then, found = Catalog(), Findings()\n    archive = shared_archive(cfg.root) if present else None',
     '''    compare = baseline and (present or any(_bytes_at(cfg, baseline, name) is not None for name in CATALOG_FILES))
    then, found = catalog(cfg, baseline) if compare else Catalog(), Findings()
    now, then = linked_catalog(cfg, graph, now, change=change, previous=then)
    archive = shared_archive(cfg.root) if present else None'''),
    ('''    if baseline and (present or any(_bytes_at(cfg, baseline, name) is not None for name in CATALOG_FILES)):
        then = catalog(cfg, baseline)
        started = perf_counter()''', '''    if compare:
        started = perf_counter()'''),
    ('    if not present:\n        return found\n    governed =', '    if not present:\n        found.issues = list(now.issues)\n        return found\n    governed ='),
    ('[*now.known.values(), *governed], change, semantic_rules=True)', '[*now.known.values(), *governed], change, semantic_rules=True, previous=then)'),
])
edit('intent/signals.py', [('    line = Line(\'impact\', name, text=text, step=RULE_SITE_STEP, places=places,',
                            """    step = RULE_SITE_STEP if said.holds else 'check the source and its scope before relying on this rule'
    line = Line('impact', name, text=text, step=step, places=places,""")])

