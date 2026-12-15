from pathlib import Path

def edit(path, chunks):
    f = Path('flowguard') / path
    text = f.read_text()
    for before, after in chunks:
        assert text.count(before) == 1, before
        text = text.replace(before, after)
    f.write_text(text)


edit('intent/anchor_syntax.py', [
    ('(sensor|states|event|owner|same|together|writers)', '(sensor|states|event|owner|same|together|writers|rule)'),
    ('def source_facts(tree,', '''def rule_pointer(identifier, line, *, name='', test='', reason=''):
    """One local link, separate from executable anchors and their comparison inputs."""
    from .sources import CATALOG_ID
    identifier = identifier.strip()
    if not re.fullmatch(CATALOG_ID, identifier):
        reason = 'expected a single rule id'
    if not name and not test and not reason:
        reason = 'put the comment on its own line directly above one named function or test'
    return dict(id=identifier, line=line, name=name, test=test, problem=reason)


def source_facts(tree,'''),
    ('    definitions, entries, problems = _definitions(tree), [], []', '''    definitions, entries, problems = _definitions(tree), [], []
    pointers = []'''),
    ('        line, column = token.start\n        if spelling', '''        line, column = token.start
        if spelling == 'rule':
            targets = following(line, column) if not token.line[:column].strip() else []
            name = targets[0][0] if len(targets) == 1 else ''
            pointers.append(rule_pointer(body, line, name=name))
            continue
        if spelling'''),
    ("    return {'anchors': entries, 'anchor_issues': [asdict(p) for p in problems]} if entries or problems else {}",
     """    facts = {'anchors': entries, 'anchor_issues': [asdict(p) for p in problems]} if entries or problems or pointers else {}
    if pointers:
        facts['rule_pointers'] = pointers
    return facts"""),
])
edit('structure/store.py', [('                                  "anchors", "anchor_issues",',
                             '                                  "anchors", "anchor_issues", "rule_pointers",')])
edit('intent/anchors.py', [("graph._kinds('anchors', 'anchor_issues', 'field_types')",
                            "graph._kinds('anchors', 'anchor_issues', 'field_types', 'rule_pointers')")])

helper = r'''_RULE_COMMENT = re.compile(r'//\s*flowguard:\s*rule\b\s*(.*)')


def _linked_function(target):
    """Only unwrap a declaration and its single initializer. Never reach into an argument or a later statement."""
    if target.type == 'export_statement':
        target = target.child_by_field_name('declaration') or target.child_by_field_name('value')
    if target and target.type in ('lexical_declaration', 'variable_declaration'):
        entries = [child for child in target.named_children if child.type == 'variable_declarator']
        target = entries[0] if len(entries) == 1 else None
    if target and (target.type in FIELD_KEYS or target.type in ('variable_declarator', 'pair')):
        target = target.child_by_field_name('value')
    while target and target.type == 'parenthesized_expression':
        target = next((c for c in target.named_children if c.type not in COMMENTS), None)
    return target if target and target.type in FUNCTIONS else None


def _rule_pointers(tree, source, file, declarations, test_file):
    from flowguard.intent.anchor_syntax import _declared_name, rule_pointer
    for node in walk(tree.root_node):
        if node.type not in ('comment', 'line_comment'):
            continue
        marker = _RULE_COMMENT.fullmatch(text(node, source))
        if marker is None:
            continue
        target = node.next_named_sibling
        while target and target.type in COMMENTS:
            target = target.next_named_sibling
        symbol = test = ''
        if (target and not source[node.start_byte - node.start_point.column:node.start_byte].strip()
                and node.parent.type in ('program', 'statement_block', 'class_body', 'object')):
            function = _linked_function(target)
            if function and function.id in declarations:
                row = declarations[function.id]
                if not row['raw']['name'].startswith('<'):
                    symbol = _declared_name(file, row['qual'], row['raw'])
            elif test_file and target.type == 'expression_statement':
                test = _test_label(target, source)
        yield rule_pointer(marker[1], node.start_point.row + 1, name=symbol, test=test)


def _test_label(statement, source):
    """Display a static Vitest-style test title as a reading aid. No claim of registration or execution."""
    suites = []
    for current in (statement, *ancestors(statement)):
        if current.type != 'expression_statement':
            continue
        call = current.named_child(0)
        if not call or call.type != 'call_expression':
            return ''
        callee = text(call.child_by_field_name('function'), source)
        if callee not in (('test', 'it') if not suites else ('describe', 'suite')):
            return ''
        args = call.child_by_field_name('arguments')
        values = [child for child in args.named_children if child.type not in COMMENTS] if args else []
        if len(values) < 2 or values[1].type not in FUNCTIONS:
            return ''
        fixed, value = literal(values[0], source)
        if not fixed or not isinstance(value, str) or not value or not value.isprintable():
            return ''
        suites.append(value)
    return ' > '.join(reversed(suites))


'''
helper=helper.replace('    suites = []\n    for current in (statement, *ancestors(statement)):', '''    def enclosing():
        current = statement
        while current:
            yield current
            current = current.parent
    suites = []
    for current in enclosing():''')
edit('structure/readers/ecma.py', [
    ('def extract(root, rel, data, module, is_test):', helper+'def extract(root, rel, data, module, is_test):'),
    ('    source, tree = parse(data, language)\n    handed_on', '''    source, tree = parse(data, language)
    linked = {} if b'flowguard:' in data and b'rule' in data else None
    handed_on'''),
    ("            out['nodes'].append(row)\n            container = node.parent",
     """            out['nodes'].append(row)
            if linked is not None and not is_class:
                linked[node.id] = row
            container = node.parent"""),
    ("        out.update(foreign_owners(source.decode('utf-8'), module, rel, is_test=is_test, functions=out['nodes']))",
     """        out.update(foreign_owners(source.decode('utf-8'), module, rel, is_test=is_test, functions=out['nodes']))
        if linked is not None and not tree.root_node.has_error:
            pointers = list(_rule_pointers(tree, source, rel, linked, is_test))
            if pointers:
                out['rule_pointers'] = pointers""")
])

