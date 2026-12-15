from pathlib import Path
exec(Path('../audit/u1b/reader.py').read_text().split("edit('intent/anchor_syntax.py',")[0])

helper = '''def _linked_tests(graph, index, node):
    """Exact declared links. A stale selector remains visible alongside its diagnostic."""
    linked = [a for a in index.entries if a.calibrated_by and a.target == node['id']]
    if not linked:
        return
    yield from dict.fromkeys(f'test link at {a.file}:{a.line}: calibrated_by={a.calibrated_by} (name only)'
                             for a in linked)
    for place, reason in _calibration_inputs(graph, linked):
        yield f'input problem at {place}: calibrated_by {reason}'


'''
edit('intent/cli.py', [
    ('def _source_pointers(index,', helper+'def _source_pointers(index,'),
    ('    if found.known or pending:\n        with closing(build(cfg.root, roots=cfg.roots)) as graph:\n            if found.known:',
    '''    if found.known or pending or rules and not compact:
        with closing(build(cfg.root, roots=cfg.roots)) as graph:
            if rules and not compact:
                from .sources import linked_catalog
                found, _ = linked_catalog(cfg, graph, found)
                rules = [found.rules[rule.id] for rule in rules]
            if found.known:'''),
    ("        lines.extend(f'    site {site}' for site in rule.sites)", """        lines.extend(f'    site {site}' for site in rule.sites)
        lines.extend(f'    test link {test} (name only)' for test in rule.test_links)"""),
    ('    if query not in rules and query in entries.known:', """    if query in entries.rules:
        if query not in rules and query not in entries.known:
            return show_catalog(cfg, 'rule.' + query, full, found=entries)
        print(f'also a catalog rule: python -m flowguard show rule.{query}')
    if query not in rules and query in entries.known:"""),
    ("        index = collect(graph)\n        notice = _map_notice(graph)",
    """        index = collect(graph)
        from .sources import linked_catalog
        entries, _ = linked_catalog(cfg, graph, entries)
        notice = _map_notice(graph)"""),
    ('    governed, nearby = _catalog_site_context(graph, found, path, located, site)',
    """    if located and located['id'] not in anchored:
        lines.extend(_linked_tests(graph, index, located))
    governed, nearby = _catalog_site_context(graph, found, path, located, site)"""),
    ('''                node = graph.node(ident)
                views += _node_lines(graph, node, ident, full=full, again=ident, writes=writes, callers=callers)''',
    '''                node = graph.node(ident)
                if not site and node['kind'] in ('function', 'method'):
                    governed, _ = _catalog_site_context(graph, entries, None, node, None)
                    for rule in _governing_rule_lines(cfg, entries, governed):
                        views.append(f'{node["file"]}:{node["qual"]}: {rule}')
                    views.extend(_linked_tests(graph, index, node))
                views += _node_lines(graph, node, ident, full=full, again=ident, writes=writes, callers=callers)'''),
    ('''    result = _ledger_result(cfg, baseline)
    changes = fallbacks.loosened_lines(result) + sources.catalog_changes(cfg, baseline)''',
    '''    if baseline and sources.catalog_files(cfg):
        from .owners import Change
        with closing(build(cfg.root, roots=cfg.roots)) as graph:
            result = (fallbacks.evaluate(cfg, graph, baseline=baseline) if fallbacks.path(cfg).is_file()
                      else fallbacks.absent(cfg, baseline))
            current, old = sources.linked_catalog(cfg, graph, sources.catalog(cfg), change=Change(cfg, graph, baseline),
                                                  previous=sources.catalog(cfg, baseline))
            changes = sources.catalog_changes(cfg, baseline, before=old, current=current, graph=graph)
    else:
        result = _ledger_result(cfg, baseline)
        changes = sources.catalog_changes(cfg, baseline)
    changes = fallbacks.loosened_lines(result) + changes''')
])
edit('../tests/intent_engine/test_rule_sites.py', [
    ("    assert _impact(output) == f'impact: rule.r at fees.py:late_fee: its source does not hold -> {STEP}'",
    """    assert _impact(output) == ('impact: rule.r at fees.py:late_fee: its source does not hold -> '
                               'check the source and its scope before relying on this rule')"""),
])

