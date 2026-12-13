"""Run the registered public English lookup probes through FlowGuard's full show route."""

import argparse
import ast
from contextlib import closing, redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory


PROOF = Path(__file__).resolve().parents[2] / 'proof' / 'lookup-scope'
REGISTERED = {'synthetic-hardset.json', 'scopes.json', 'scope-plan.md', 'scope-supplement.md'}
SUGGESTION = re.compile(r'^rule\.([A-Za-z0-9_-]+) \(may apply\)(?=$|[:\s])')
OMITTED = re.compile(r'^\.\.\. [1-9][0-9]* more lines\b')
GROUP_SIZES = {'given': 12, 'rewrites': 12, 'control': 3, 'near': 6, 'ordinary': 6, 'task': 3}


def registered_inputs():
    manifest = dict(line.split()[::-1] for line in (PROOF / 'registration.sha256').read_text().splitlines())
    assert manifest.keys() == REGISTERED, sorted(manifest)
    payloads = {}
    for name, digest in manifest.items():
        path = PROOF / name
        assert path.resolve() == path, path
        payloads[name] = path.read_bytes()
        assert sha256(payloads[name]).hexdigest() == digest, name
    return json.loads(payloads['synthetic-hardset.json']), json.loads(payloads['scopes.json']), manifest


def source_identity(repo, expected_tree):
    def git(*args):
        return subprocess.check_output(['git', '-C', str(repo), *args], timeout=60)

    assert Path(git('rev-parse', '--show-toplevel').decode().strip()).resolve() == repo, repo
    assert git('diff', '--name-only', '-z') == b'', 'The checkout has unstaged changes'
    assert git('ls-files', '--others', '--exclude-standard', '-z') == b'', 'The checkout has untracked files'
    tree = git('write-tree').decode('ascii').strip()
    assert tree == expected_tree, (expected_tree, tree)
    return {
        'commit': git('rev-parse', 'HEAD').decode('ascii').strip(),
        'tree': tree,
        'diff_sha256': sha256(git('diff', '--binary', '--no-ext-diff', 'HEAD')).hexdigest(),
    }


def read_labels(lines, allowed):
    labels = []
    for line in lines:
        match = SUGGESTION.match(line)
        if match:
            ident = match[1]
            assert ident in allowed and ident not in labels, line
            labels.append(ident)
        else:
            assert not (line.startswith('rule.') and ' (may apply)' in line), line
    return labels


def extraction_controls():
    lines = [
        'rule.second (may apply): a pointer (python -m flowguard show rule.first)',
        '    rule.first (may apply): an indented quotation',
        'word matches: rule.first (may apply)',
        'rule.second: a record with no tentative marker',
        'rule.first (may apply) (owner; read whole quote)',
    ]
    assert read_labels(lines, {'first', 'second'}) == ['second', 'first']
    assert read_labels(['show a task', 'no matching names or rules'], {'first'}) == []
    rejected = ('rule.unknown (may apply): unknown ID', 'rule.first ... (may apply): truncated ID')
    for line in rejected:
        try:
            read_labels([line], {'first'})
        except AssertionError:
            pass
        else:
            raise AssertionError(f'An ambiguous-output control was incorrectly accepted: {line}')
    try:
        read_labels([lines[-1], lines[-1]], {'first'})
    except AssertionError:
        pass
    else:
        raise AssertionError('A duplicate tentative suggestion was incorrectly accepted')


def capture_show(show, cfg, phrase):
    stdout, stderr = StringIO(), StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = show(cfg, phrase, full=True)
    output = stdout.getvalue()
    assert code == 0 and not stderr.getvalue() and output.strip(), (phrase, code, stderr.getvalue(), output)
    lines = output.splitlines()
    assert not any(OMITTED.match(line) for line in lines), (phrase, lines)
    return output, lines


def exercise(show, cfg, case, extra, controls, allowed):
    target = case['target']
    entries = {}
    entry_cases = {
        f'rule.{target}': f'rule.{target}:',
        'unlistedpinwheel': 'not on the map:',
        'make_card': 'cards.py:1',
        'cards.py': 'module cards.py:',
    }
    for name, needle in entry_cases.items():
        _, lines = capture_show(show, cfg, name)
        assert any(needle in line for line in lines), (name, lines)
        assert not read_labels(lines, allowed), (name, lines)
        entries[name] = lines

    groups = (
        ('given', case['given_task']), ('rewrites', case['agent_rewrites']), ('control', controls),
        ('near', extra['near']), ('ordinary', extra['ordinary']), ('task', extra['task']),
    )
    rows = []
    for group, prompts in groups:
        negative = group in ('near', 'ordinary')
        for number, row in enumerate(prompts, 1):
            phrase = row[1] if negative else row if group == 'task' else row['text']
            output, lines = capture_show(show, cfg, phrase)
            assert len(lines) > 1 and lines[0] == f'show {phrase}', (target, group, number, lines)
            matches = read_labels(lines[1:], allowed)
            map_miss = any(line.startswith('not on the map:') for line in lines[1:])
            no_match = 'no matching names or rules' in lines[1:]
            shared = [i for i, line in enumerate(lines) if line.startswith('word matches: the ')]
            assert len(shared) <= 1 and all(i < len(lines) - 1 for i in shared), (phrase, lines)
            assert matches or map_miss or no_match or shared, (target, group, number, lines)
            assert not (no_match and (matches or shared or map_miss)), (phrase, lines)
            assert not (map_miss and (matches or shared)), (phrase, lines)
            ranks = {ident: index for index, ident in enumerate(matches, 1)}
            rank = ranks.get(target)
            result = dict(scenario=target, group=group, index=number, query=phrase,
                          query_hash=sha256(phrase.encode('utf-8')).hexdigest(), matches=matches,
                          ranks=ranks, rank=rank, map_miss=map_miss, no_match=no_match,
                          response_lines=lines, response_hash=sha256(output.encode('utf-8')).hexdigest())
            if negative:
                alternative = row[0]
                assert alternative != target and alternative in allowed, row
                alternative_rank = ranks.get(alternative)
                result.update(alternative=alternative, alternative_rank=alternative_rank,
                              alternative_first=alternative_rank == 1, alternative_seen=alternative_rank is not None)
            if group == 'given':
                expectation = row['expected']
                other_rank = ranks.get(expectation.get('before'))
                result['ok'] = rank is not None and rank <= expectation['max_rank'] and (
                    other_rank is None or rank < other_rank)
            if group == 'control':
                first = row['expected'].get('first')
                # A map refusal is a separate outcome. It cannot satisfy an expected empty rule result.
                result['ok'] = not map_miss and (matches[:1] == [first] if first else not matches)
            rows.append(result)
    return rows, entries


def summarize(rows):
    assert len(rows) == len({row['query_hash'] for row in rows}) == 42
    counts = {}
    for group, size in {**GROUP_SIZES, 'negative': 12}.items():
        subset = [row for row in rows if row['group'] == group or (
            group == 'negative' and row['group'] in ('near', 'ordinary'))]
        assert len(subset) == size, (group, len(subset))
        counts[group] = dict(
            rows=size,
            at={str(cap): sum(row['rank'] is not None and row['rank'] <= cap for row in subset)
                for cap in (1, 2, 3, 4)},
            anywhere=sum(row['rank'] is not None for row in subset),
            map_miss=sum(row['map_miss'] for row in subset),
        )
        for field in ('ok', 'alternative_first', 'alternative_seen'):
            if all(field in row for row in subset):
                counts[group][field] = sum(row[field] for row in subset)
    return counts


def audit(repo, fixture, scopes, tmp_root, kind):
    from flowguard.intent import cli, sources
    from flowguard.intent.config import load_config
    from flowguard.map.requests import store_request
    from flowguard.structure import build
    from tests.intent_engine.test_catalog import _commit

    assert Path(cli.__file__).resolve().is_relative_to(repo), cli.__file__
    assert Path(sources.__file__).resolve().is_relative_to(repo), sources.__file__
    rows, entry_controls = [], {}
    for case in fixture['scenarios']:
        target = case['target']
        extra = scopes[target]
        with TemporaryDirectory(prefix=f'flowguard-{kind}-', dir=tmp_root) as staging:
            root = Path(staging)
            sites = [f'cards.py:part_{i}' for i in range(extra['sites'])]
            code = 'def make_card(): return 1\n' + ''.join(
                f'# flowguard: rule {target}\ndef part_{i}(): return {i + 2}\n' for i in range(extra['sites']))
            rule_blocks, doc = [], []
            for i, entry in enumerate(case['catalog'], 1):
                ident, text = entry['id'], entry['text']
                if kind == 'quote':
                    source = f'R{i}'
                    store_request(root, text.encode('utf-8'), identifier=source)
                else:
                    doc.append(text)
                    source = 'doc SPEC.txt'
                quoted = json.dumps(text)
                citation = json.dumps(f'{source} {quoted}')
                rule_blocks.append(f'[rule.{ident}]\ntext = {quoted}\nsource = {citation}\n')
            _commit(root, {
                'pyproject.toml': '[tool.flowguard]\nauthority_docs = ["SPEC.txt"]\n',
                '.flowguard/rules.toml': '\n'.join(rule_blocks),
                'SPEC.txt': '\n'.join(doc) + '\n',
                'cards.py': code,
            })
            cfg = load_config(root)
            catalog = sources.catalog(cfg)
            assert not catalog.issues, catalog.issues
            assert list(catalog.rules) == [entry['id'] for entry in case['catalog']], target
            declared = [f'cards.py:{node.name}' for node in ast.parse(code).body if node.lineno > 1 and
                        code.splitlines()[node.lineno - 2] == f'# flowguard: rule {target}']
            assert declared == sites and code.count('# flowguard: rule ') == len(sites), target
            with closing(build(root, workers=1)) as graph:
                mapped = {f'{file}:{name}' for file, name in graph.con.execute('SELECT file, qual FROM node')}
                assert set(sites) <= mapped, (target, sites, mapped)
            controls = [row for row in fixture['controls'] if row['scenario'] == case['name']]
            measured, entries = exercise(cli.show, cfg, case, extra, controls, set(catalog.rules))
            rows.extend(measured)
            entry_controls[target] = entries
    return dict(rows=rows, counts=summarize(rows), entry_controls=entry_controls)


def main():
    if not __debug__:
        raise RuntimeError('Run without Python optimization so all verification assertions are active')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repo', type=Path, help='Path to the FlowGuard checkout to import')
    parser.add_argument('tree', help='Exact expected git write-tree SHA, including any staged candidate')
    parser.add_argument('output', type=Path, help='New JSON report path outside the checkout')
    parser.add_argument('--tmp-root', type=Path, required=True, help='Existing disposable directory outside the checkout')
    args = parser.parse_args()
    repo, output, tmp_root = (path.resolve() for path in (args.repo, args.output, args.tmp_root))
    assert re.fullmatch(r'[0-9a-f]{40}', args.tree), args.tree
    assert not output.is_relative_to(repo) and not tmp_root.is_relative_to(repo), 'Keep fixtures and receipts outside source'
    assert not output.exists() and tmp_root.is_dir(), (output, tmp_root)
    identity = source_identity(repo, args.tree)
    fixture, scopes, manifest = registered_inputs()
    extraction_controls()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(repo))
    try:
        measurements = {kind: audit(repo, fixture, scopes, tmp_root, kind) for kind in ('doc', 'quote')}
        key = lambda row: (row['scenario'], row['group'], row['index'], row['query_hash'])
        assert [key(row) for row in measurements['doc']['rows']] == [
            key(row) for row in measurements['quote']['rows']]
    finally:
        assert source_identity(repo, args.tree) == identity, 'The source identity changed during the run'
    record = {**identity, 'registered_inputs': manifest, 'full': True, **measurements}
    with output.open('x', encoding='utf-8') as stream:
        json.dump(record, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    for kind, measure in measurements.items():
        print(f"{kind}: {len(measure['rows'])} reported queries; {sum(row['map_miss'] for row in measure['rows'])} map misses")


if __name__ == '__main__':
    main()
